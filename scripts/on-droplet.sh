#!/bin/sh
# Sync this repo to your bench droplet and run a command there from the repo root.
#   ./scripts/on-droplet.sh <command>
set -e
# BENCH_HOST (required) is the ssh alias of the droplet.
cd "$(dirname "$0")/.."
rsync -a --delete --exclude .venv --exclude .git --exclude __pycache__ --exclude .ultragoal --exclude logs --exclude /bridge/log.key ./ "${BENCH_HOST:?set BENCH_HOST to your droplet ssh alias}":crusader-bench/
# A droplet-side .venv (uv venv + pip install -e sdk pettingzoo verifiers) is activated when present.
exec ssh "${BENCH_HOST:?set BENCH_HOST to your droplet ssh alias}" "cd crusader-bench && if [ -f .venv/bin/activate ]; then . .venv/bin/activate; fi && $*"
