#!/bin/sh
# Run a droplet command with OPENROUTER_API_KEY set, the key piped from op-agent over ssh stdin
# (never on a command line, in a file or in a log). Syncs the repo first like on-droplet.sh.
#   ./scripts/with-or-key.sh python3 tools/or_usage.py
set -e
# BENCH_HOST picks the droplet (ssh alias); default crusader-bench, the Practice Mode Labs one is crusader-bench-pml.
cd "$(dirname "$0")/.."
rsync -a --exclude .venv --exclude .git --exclude __pycache__ --exclude .ultragoal ./ "${BENCH_HOST:-crusader-bench}":crusader-bench/
/Users/switkowski/bin/op-agent read 'op://Agent Secrets/openrouter-api-key/credential' |
  ssh "${BENCH_HOST:-crusader-bench}" "read -r OPENROUTER_API_KEY; export OPENROUTER_API_KEY; cd crusader-bench && $*"
