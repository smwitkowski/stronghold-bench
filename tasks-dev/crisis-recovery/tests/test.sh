#!/bin/bash
# Scores the bridge's signed log, collected from the game container after the agent stopped.
mkdir -p /logs/verifier
echo '{"reward": 0.0}' > /logs/verifier/reward.json
python3 /opt/bench/verifier/score.py /tests/expected.json /var/lib/bench/log.jsonl /logs/verifier/reward.json
