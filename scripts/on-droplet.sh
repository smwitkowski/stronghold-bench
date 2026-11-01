#!/bin/sh
# Sync this repo to the crusader-bench droplet and run a command there from the repo root.
#   ./scripts/on-droplet.sh python3 tools/real_smoke.py speed
set -e
cd "$(dirname "$0")/.."
rsync -a --exclude .venv --exclude .git --exclude __pycache__ --exclude .ultragoal --exclude logs ./ crusader-bench:crusader-bench/
exec ssh crusader-bench "cd crusader-bench && $*"
