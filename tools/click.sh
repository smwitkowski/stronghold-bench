#!/bin/sh
# usage: click.sh NAME X Y  -> slow click (the game ignores instant xdotool clicks), then screenshot
docker exec sc xdotool mousemove $2 $3 sleep 0.3 mousedown 1 sleep 0.2 mouseup 1
WAIT=${WAIT:-4} /root/shot.sh $1
