#!/bin/sh
# Build the private real-game image on the droplet; game files never enter git.
set -e
cd "$(dirname "$0")/.."
sh scripts/check-game-files.sh /root/games/crusader /root/ucp3/UCP3-3.0.7-77c6accf14.zip
# This key is baked into the private image only and is ignored by git.
key=$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')
printf %s "$key" > bridge/log.key
chmod 600 bridge/log.key
docker build -q --build-context game=/root/games/crusader --build-context ucp3=/root/ucp3/x \
  --build-context bridge=bridge -f docker/crusader-base.Dockerfile \
  -t "${IMAGE_TAG:-crusader-base:rl-v2}" .
