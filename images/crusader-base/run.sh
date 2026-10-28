#!/bin/sh
# Start a 16-bit virtual display (the game blits 16-bit pixels; at 24-bit Wine gives it a null surface),
# a VNC server for watching (port 5900), then the game.
rm -f /tmp/.X99-lock
Xvfb :99 -screen 0 1024x768x16 &
sleep 1
x11vnc -display :99 -forever -nopw -quiet -rfbport 5900 &
# UCP3 developer mode: lets UCP3 load our unsigned bench-bridge folder module. Approved for this
# private container only; the agent never runs in it.
exec wine "Stronghold Crusader.exe" --ucp-no-security
