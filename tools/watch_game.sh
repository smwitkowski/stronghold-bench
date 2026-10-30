#!/bin/sh
# Live view of a running trial's game screen, played locally with ffplay. Read-only: it grabs the X display the way
# film.py's recorder does (a recorder-only film of campaign-1 matched its unfilmed run), never draws or moves the view.
# The game redraws only around its 50-tick pauses, so the picture updates in steps.
#   sh tools/watch_game.sh [trial-name-part]     (default: the newest running trial)
ssh crusader-bench "c=\$(docker ps --format '{{.Names}}' | grep -i '${1:-}.*__env-game' | head -1);
pid=\$(docker top \$c -eo pid,rss,args | grep -i 'crusader.exe' | sort -k2 -n | tail -1 | cut -d' ' -f1);
nsenter -t \$pid -n -i ffmpeg -loglevel error -f x11grab -framerate 5 -video_size 1024x768 -i :99 \
  -c:v libx264 -preset ultrafast -tune zerolatency -f mpegts -" | ffplay -loglevel error -window_title crusader-live -fflags nobuffer -
