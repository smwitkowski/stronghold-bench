#!/bin/sh
# Check bring-your-own game files (and UCP3) against the exact build the benchmark is pinned to.
#   sh scripts/check-game-files.sh <game dir> [<UCP3 zip>]
# The game dir is your Stronghold Crusader install (it must hold "Stronghold Crusader.exe", Crusader 1.41 HD).
set -e
exe_want=3bb0a8c1e72331b3a30a5aa93ed94beca0081b476b04c1960e26d5b45387ac5a
ucp_want=a979816e4475e054b46b2f2793ef6a2109cfd03bf650e58e2b2f764804a8c105  # UCP3-3.0.7-77c6accf14.zip
exe=$(sha256sum "$1/Stronghold Crusader.exe" | cut -d' ' -f1)
[ "$exe" = "$exe_want" ] || { echo "GAME-FILES WRONG: exe sha256 $exe, need $exe_want (Crusader 1.41 HD)"; exit 1; }
if [ -n "$2" ]; then
  ucp=$(sha256sum "$2" | cut -d' ' -f1)
  [ "$ucp" = "$ucp_want" ] || { echo "UCP3 WRONG: zip sha256 $ucp, need $ucp_want (UCP3 3.0.7)"; exit 1; }
fi
echo "GAME-FILES OK${2:+ (UCP3 OK)}"
