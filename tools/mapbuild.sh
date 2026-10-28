#!/bin/sh
# usage: mapbuild.sh NAME TAB_X ICON_X ICON_Y MAP_X MAP_Y -> place via UI, print the queued params
P=$(cat /tmp/params.txt 2>/dev/null)
WAIT=1 /root/click.sh mb-tab $2 748 >/dev/null
WAIT=1 /root/click.sh mb-icon $3 $4 >/dev/null
WAIT=2 /root/click.sh mb-$1 $5 $6 >/dev/null
N=$(python3 /root/memscan.py read 01997FB8 6 | cut -d" " -f2 | tr "\n" " ")
[ "$N" = "$P" ] && echo "$1: NOT PLACED (params unchanged)" || echo "$1: $N"
echo "$N" > /tmp/params.txt
