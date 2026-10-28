#!/bin/sh
# Build the shared images every task uses. Run from anywhere.
set -e
cd "$(dirname "$0")/.."
docker build -f images/game/Dockerfile -t crusader-bench/game:latest .
docker build -f images/agent/Dockerfile -t crusader-bench/agent:latest .
