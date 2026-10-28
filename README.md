# Crusader-Bench

A Harbor dataset in which coding agents play Stronghold Crusader by writing Python against `crusader-sdk`
(or by calling the same commands through MCP). Game time moves only when the agent calls `advance(ticks)`.

**Status: the harness runs end to end against a stand-in simulator (`bridge/sim.py`), not the real game.**
M0 (Crusader 1.41 under Wine + Xvfb, read through a UCP3 module) is still to do. The real backend
replaces `sim.Game` behind the same interface; nothing else changes.

| Path | What |
| --- | --- |
| `bridge/server.py` | bench-bridge: REST `/api/<cmd>`, MCP `/mcp` and `/health` on port 8000; HMAC-chained log in `/var/lib/bench` |
| `bridge/sim.py`, `bridge/scenarios/` | stand-in engine and authored start states |
| `sdk/` | `crusader-sdk` (standard library only) |
| `docs/README.md` | agent-facing reference, installed at `/bench/docs` |
| `verifier/score.py` | checks the log chain and scenario hash, recomputes the metric, writes `reward.json` |
| `images/` | `crusader-bench/game` (sidecar + verifier base) and `crusader-bench/agent` |
| `tasks/` | econ-food-rate, econ-tax-floor, crisis-recovery, defense-siege |
| `scripts/calibrate.py` | runs a task's oracle locally over several seeds; `--write` sets the score that counts as 1.0 |

The agent container can reach the game only on port 8000. Harbor collects `/var/lib/bench` from the
game container after the agent container stops, and a separate verifier container scores it.
Reward is `(raw - baseline) / (oracle - baseline)`, capped at 1, times a hard gate (town survives,
lord survives, popularity floor held).

```sh
./scripts/build-images.sh
harbor run -p tasks -a oracle   # 1.0 on every task
harbor run -p tasks -a nop      # 0.0 on every task
harbor run -p tasks -a claude-code -m <model> -k 5
```

Log keys live in each task's `tests/expected.json` and `environment/docker-compose.yaml`, which the agent never
sees. Rotate them before publishing the tasks.
