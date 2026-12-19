#!/bin/sh
# Sync this repo to your bench droplet and run a command there from the repo root.
#   ./scripts/on-droplet.sh <command>
set -e
# BENCH_HOST (required) is the ssh alias of the droplet.
cd "$(dirname "$0")/.."
# Keep private saves on the receiver when syncing a clean clone. Local saves still transfer.
rsync -a --delete --filter='P /bridge/saves/*.sav' --exclude .venv --exclude .git --exclude __pycache__ --exclude .ultragoal --exclude logs --exclude /bridge/log.key --exclude '*results*' --exclude runs/ --exclude spend.jsonl --exclude usage.jsonl ./ "${BENCH_HOST:?set BENCH_HOST to your droplet ssh alias}":crusader-bench/
# A droplet-side .venv is activated when present. Hold the lock for the full command.
exec ssh "$BENCH_HOST" "( flock -n 9 || { echo 'stronghold-bench is locked by another run' >&2; exit 1; }; cd crusader-bench && if [ -f .venv/bin/activate ]; then . .venv/bin/activate; fi && $* ) 9>/var/lock/stronghold-bench.lock"
