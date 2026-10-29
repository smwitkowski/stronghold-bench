#!/bin/bash
# Scores the bridge's signed log, collected from the game container after the collect hook ran the
# game out to the horizon. The log key comes from the image build (tests/log.key, never in git).
mkdir -p /logs/verifier
echo '{"reward": 0.0}' > /logs/verifier/reward.json
python3 /opt/bench/verifier/score.py /tests/expected.json /var/lib/bench/log.jsonl /logs/verifier/reward.json /tests/log.key
