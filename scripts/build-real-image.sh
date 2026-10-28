#!/bin/sh
# Build the private real-game image on the droplet (game files and UCP3 come from /root, never git).
set -e
cd "$(dirname "$0")/.."
docker build -q --build-context game=/root/games/crusader --build-context ucp3=/root/ucp3/x \
  --build-context bridge=bridge -t crusader-base:1.41 images/crusader-base
