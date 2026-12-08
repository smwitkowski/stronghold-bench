#!/bin/sh
# Start a 16-bit virtual display (the game blits 16-bit pixels; at 24-bit Wine gives it a null surface),
# a VNC server for watching (port 5900) only when VNC=1 (never in scored runs), then the game. With SCENARIO set, also serve bench-bridge on
# port 8000; it drives the menus into the match itself.
rm -f /tmp/.X99-lock
Xvfb :99 -screen 0 1024x768x16 &
sleep 1
[ "$VNC" = 1 ] && x11vnc -display :99 -forever -shared -nopw -noxdamage -wait 10 -defer 10 -quiet -rfbport 5900 &
# UCP3 developer mode: lets UCP3 load our unsigned bench-bridge folder module. Approved for this
# private container only; the agent never runs in it.
if [ -z "$SCENARIO" ]; then
  exec wine "Stronghold Crusader.exe" --ucp-no-security
fi
wine "Stronghold Crusader.exe" --ucp-no-security &
cd /opt/bench/bridge && exec python3 server.py
