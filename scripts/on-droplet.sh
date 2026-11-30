#!/bin/sh
# Sync this repo to the crusader-bench droplet and run a command there from the repo root.
#   ./scripts/on-droplet.sh <command>
set -e
# BENCH_HOST picks the droplet (ssh alias); default crusader-bench, the Practice Mode Labs one is crusader-bench-pml.
cd "$(dirname "$0")/.."
rsync -a --delete --exclude .venv --exclude .git --exclude __pycache__ --exclude .ultragoal --exclude logs --exclude /bridge/log.key ./ "${BENCH_HOST:-crusader-bench}":crusader-bench/
# A droplet-side .venv (uv venv + pip install -e sdk pettingzoo verifiers) is activated when present.
exec ssh "${BENCH_HOST:-crusader-bench}" "cd crusader-bench && if [ -f .venv/bin/activate ]; then . .venv/bin/activate; fi && $*"
