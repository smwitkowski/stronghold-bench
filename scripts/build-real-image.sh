#!/bin/sh
# Build the private real-game image on the droplet (game files and UCP3 come from /root, never git).
set -e
cd "$(dirname "$0")/.."
sh scripts/check-game-files.sh /root/games/crusader /root/ucp3/UCP3-3.0.7-77c6accf14.zip
# A fresh log key per build: baked into the game image and into each real task's verifier, never in git.
# ladders-level6: skirmish-ai-real-v7 is the first *-v7; the other level-6 rungs (skirmish-*-real-v3, trail-*-v3) match *-v3.
key=$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')
printf %s "$key" > bridge/log.key
for t in tasks/*-real tasks/*-parity tasks/*-parity-no* tasks-dev/trail-1 tasks-dev/trail-1-rt tasks-dev/trail-2 tasks-dev/trail-3 tasks-dev/trail-4 tasks-dev/trail-5 tasks-dev/trail-6 tasks-dev/trail-7 tasks-dev/trail-8 tasks-dev/trail-22 tasks-dev/campaign-1 tasks-dev/skirmish-*-real tasks/*-v2 tasks-dev/*-v2 tasks/*-v3 tasks/*-v4 tasks/*-v5 tasks/*-v6 tasks/*-v7 tasks-dev/*-v3 tasks-dev/*-v4; do printf %s "$key" > "$t/tests/log.key"; done
docker build -q --build-context game=/root/games/crusader --build-context ucp3=/root/ucp3/x \
  --build-context bridge=bridge -t crusader-base:1.41 images/crusader-base
