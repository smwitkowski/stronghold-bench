#!/bin/sh
# usage: shot.sh NAME [xdotool args...]  -> runs xdotool in the game container, waits, screenshots to /root/NAME.png
n=$1; shift
[ $# -gt 0 ] && docker exec sc xdotool "$@"
sleep ${WAIT:-3}
docker exec sc import -window root /tmp/s.png && docker cp sc:/tmp/s.png /root/$n.png
